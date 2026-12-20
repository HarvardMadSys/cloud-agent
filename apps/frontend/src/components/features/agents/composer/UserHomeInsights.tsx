'use client';

import { useId } from 'react';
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
 * A suggestion in the reader's language. The server words it in English; one
 * this page does not know yet keeps those words.
 */
function worded(suggestion: WorkSuggestion, t: Translator) {
  const name = SUGGESTIONS.get(suggestion.id);
  if (!name) return suggestion;
  const number = suggestion.count === 1 ? 'one' : 'other';
  return {
    title: t(`home.suggestion.${name}.title`),
    reason: t(`home.suggestion.${name}.reason.${number}`, { count: suggestion.count }),
    action: t(`home.suggestion.${name}.action`),
  };
}

export function UserHomeInsights({
  view,
  loading,
  error,
  onRetry,
}: {
  view: WorkInsights | null;
  loading: boolean;
  error: boolean;
  onRetry: () => void;
}) {
  const t = useT();
  const headingId = useId();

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
      ) : view?.suggestions.length ? (
        <ul className="mt-4 grid gap-3 sm:grid-cols-2">
          {view.suggestions.map((suggestion) => {
            const { title, reason, action } = worded(suggestion, t);
            return (
              <li
                key={suggestion.id}
                className="rounded-xl border border-border bg-surface-raised p-4 shadow-xs transition-[border-color,box-shadow] hover:border-border-control hover:shadow-sm"
              >
                <h3 className="break-words text-sm font-medium text-foreground">{title}</h3>
                <p className="mt-2 whitespace-pre-wrap break-words text-xs leading-relaxed text-muted">
                  {reason}
                </p>
                <p className="mt-3 whitespace-pre-wrap break-words text-sm leading-relaxed text-foreground">
                  {action}
                </p>
              </li>
            );
          })}
        </ul>
      ) : (
        <p className="mt-4 rounded-xl border border-dashed border-border-control bg-surface-muted/50 px-4 py-5 text-center text-sm leading-relaxed text-muted">
          {t('home.suggestions.empty')}
        </p>
      )}
    </section>
  );
}
